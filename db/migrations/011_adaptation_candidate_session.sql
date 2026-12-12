-- Remove staged data as its session expires and is pruned.
BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'browser_adaptation_candidates_live_session_fk'
          AND conrelid = 'browser_adaptation_candidates'::regclass
    ) THEN
        DELETE FROM browser_adaptation_candidates c
        WHERE NOT EXISTS (
            SELECT 1 FROM browser_live_sessions s
            WHERE s.user_id = c.user_id AND s.session_id = c.session_id
        ) OR EXISTS (
            SELECT 1 FROM revoked_auth_sessions r
            WHERE r.user_id = c.user_id AND r.session_id = c.session_id
        );

        ALTER TABLE browser_adaptation_candidates ADD CONSTRAINT browser_adaptation_candidates_live_session_fk
            FOREIGN KEY (user_id, session_id) REFERENCES browser_live_sessions (user_id, session_id) ON DELETE CASCADE;
    END IF;
END $$;

COMMIT;
