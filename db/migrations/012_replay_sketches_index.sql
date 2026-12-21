-- Indexes for per-session/shared replay sketch lookups, pruning, and activity history pagination.
BEGIN;

CREATE INDEX IF NOT EXISTS browser_replay_sketches_session
    ON browser_replay_sketches (user_id, source, session_id, id DESC);

CREATE INDEX IF NOT EXISTS browser_replay_sketches_shared_live
    ON browser_replay_sketches (user_id, id DESC)
    WHERE source = 'live' AND session_id IS NULL;

CREATE INDEX IF NOT EXISTS browser_replay_sketches_enrollment
    ON browser_replay_sketches (user_id, id)
    WHERE source = 'enrollment';

CREATE INDEX IF NOT EXISTS browser_risk_windows_user_history
    ON browser_risk_windows (user_id, received_at DESC, id DESC);

COMMIT;
