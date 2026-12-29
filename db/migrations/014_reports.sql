BEGIN;

-- 'manual': the person locked the session themselves before stepping away.
ALTER TABLE browser_live_sessions DROP CONSTRAINT IF EXISTS browser_live_sessions_reason_check;
ALTER TABLE browser_live_sessions ADD CONSTRAINT browser_live_sessions_reason_check
    CHECK (restriction_reason IS NULL
           OR restriction_reason IN ('behavior', 'idle', 'account', 'liveness', 'sign_in', 'manual'))
    NOT VALID;

-- Why each lock happened, so a report sent after unlocking can still name it.
ALTER TABLE browser_step_up_events ADD COLUMN IF NOT EXISTS reason TEXT;

-- Problems people send to the admins. facts holds check results from around the lock, never typed text.
CREATE TABLE IF NOT EXISTS session_reports (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('wrong_lock', 'missed', 'other')),
    cause TEXT CHECK (cause IN ('nothing', 'keyboard', 'mouse', 'tired')),
    message TEXT NOT NULL CHECK (length(message) <= 1000),
    confirmed BOOLEAN NOT NULL,
    facts JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reply TEXT CHECK (length(reply) <= 1000),
    done_at TIMESTAMPTZ,
    seen_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS session_reports_owner ON session_reports (user_id, id DESC);
CREATE INDEX IF NOT EXISTS session_reports_open ON session_reports (id DESC) WHERE done_at IS NULL;

COMMIT;
