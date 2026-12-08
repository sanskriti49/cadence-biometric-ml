-- A password-only login must not seed or evict another login's replay history.
-- Existing live sketches retain their original 24-hour expiry.
ALTER TABLE browser_replay_sketches ADD COLUMN IF NOT EXISTS session_id TEXT;
